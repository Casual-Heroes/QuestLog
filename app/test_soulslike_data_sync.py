import hashlib
import json
import math
from contextlib import contextmanager
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.questlog_web.nrftw_releases import DATASET_FILES as NRFTW_DATASET_FILES
from app.questlog_web.views_soulslike_data import (
    _dataset_artifact,
    api_sl_data_download,
    api_sl_data_handoff,
    api_sl_data_manifest,
    api_sl_data_reference_client,
)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _BossDb:
    def execute(self, statement, params):
        mode = params['mode']
        if mode == 'err':
            return _Rows([(
                'Margit (Stormveil Castle)', 'Margit', 'Stormveil Castle',
                'Limgrave', 'great_enemy',
            )])
        return _Rows([(
            'Godrick (Stormveil Castle)', 'Godrick', 'Stormveil Castle',
            'Limgrave', 'demigod',
        )])


class _CorrectedBossDb(_BossDb):
    def execute(self, statement, params):
        if params['mode'] == 'err':
            return _Rows([(
                'Margit (Stormveil Castle)', 'Margit', 'Stormveil Castle',
                'Stormveil Castle', 'great_enemy',
            )])
        return super().execute(statement, params)


@contextmanager
def _corrected_fake_session():
    yield _CorrectedBossDb()


@contextmanager
def _fake_session():
    yield _BossDb()


def _fake_nrftw_artifact(dataset):
    if dataset not in NRFTW_DATASET_FILES:
        return None
    content = json.dumps({
        'schema_version': 2 if dataset == 'nrftw_entities' else 1,
        'dataset': dataset,
        'game': {
            'id': 'no-rest-for-the-wicked',
            'steam_app_id': 1371980,
            'steam_build_id': '22928553',
        },
    }, separators=(',', ':')).encode('utf-8')
    digest = hashlib.sha256(content).hexdigest()
    return ({
        'revision': digest, 'sha256': digest, 'bytes': len(content),
    }, content)


class SoulslikeDataSyncTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_public_routes_are_registered(self):
        self.assertEqual(
            resolve('/api/soulslike/data/manifest/').url_name,
            'api_sl_data_manifest',
        )
        self.assertEqual(
            resolve('/api/soulslike/data/bosses_err/abc/').url_name,
            'api_sl_data_download',
        )
        self.assertEqual(
            resolve('/api/soulslike/data/handoff/').url_name,
            'api_sl_data_handoff',
        )
        self.assertEqual(
            resolve('/api/soulslike/data/reference-client/').url_name,
            'api_sl_data_reference_client',
        )
        self.assertEqual(
            resolve('/api/soulslike/data/nrftw-entity-media/rev/boss-map-icon.png').url_name,
            'api_nrftw_entity_media',
        )
        self.assertEqual(
            resolve('/api/soulslike/data/nrftw-world-media/rev/boons/100.png').url_name,
            'api_nrftw_world_media',
        )

    def test_manifest_advertises_content_addressed_public_datasets(self):
        request = self.factory.get('/api/soulslike/data/manifest/')
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ), patch(
            'app.questlog_web.views_soulslike_data.nrftw_active_artifact',
            side_effect=_fake_nrftw_artifact,
        ):
            response = api_sl_data_manifest(request)

        payload = json.loads(response.content)
        self.assertFalse(payload['account_required'])
        self.assertEqual(payload['api_version'], 1)
        self.assertEqual(payload['schema_version'], 1)
        self.assertEqual(payload['calculation_contract_version'], 1)
        expected_datasets = {
                'vanilla_calculations',
                'err_calculations',
                'aow_regulation',
                'bosses_err',
                'bosses_vanilla',
                'boss_combat',
                'err_maps',
                *NRFTW_DATASET_FILES,
        }
        if 'ms2_reference' in payload['datasets']:
            expected_datasets.add('ms2_reference')
        self.assertEqual(set(payload['datasets']), expected_datasets)
        for name, dataset in payload['datasets'].items():
            self.assertEqual(dataset['revision'], dataset['sha256'])
            self.assertEqual(len(dataset['sha256']), 64)
            self.assertIn(f'/data/{name}/{dataset["sha256"]}/', dataset['url'])
            self.assertGreater(dataset['bytes'], 0)
        self.assertEqual(response['Access-Control-Allow-Origin'], '*')
        self.assertIn('must-revalidate', response['Cache-Control'])
        self.assertIn('weapons_err', payload['live_resources'])
        self.assertIn('weapons_vanilla', payload['live_resources'])
        self.assertIn('fortunes_err', payload['live_resources'])
        self.assertIn('enkindling_err', payload['live_resources'])
        self.assertTrue(
            payload['developer_handoff']['documentation_url'].endswith(
                '/api/soulslike/data/handoff/'
            )
        )
        self.assertTrue(
            payload['developer_handoff']['reference_client_url'].endswith(
                '/api/soulslike/data/reference-client/'
            )
        )

    def test_verified_nrftw_snapshots_are_public_content_addressed_downloads(self):
        _, content = _fake_nrftw_artifact('nrftw_world')
        revision = hashlib.sha256(content).hexdigest()
        request = self.factory.get(
            f'/api/soulslike/data/nrftw_world/{revision}/'
        )
        with patch(
            'app.questlog_web.views_soulslike_data.nrftw_active_artifact',
            side_effect=_fake_nrftw_artifact,
        ):
            response = api_sl_data_download(
                request, 'nrftw_world', revision,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, content)
        self.assertEqual(json.loads(response.content)['dataset'], 'nrftw_world')
        self.assertIn('immutable', response['Cache-Control'])

    def test_developer_handoff_and_reference_client_are_public(self):
        handoff_request = self.factory.get('/api/soulslike/data/handoff/')
        handoff = api_sl_data_handoff(handoff_request)
        self.assertEqual(handoff.status_code, 200)
        self.assertTrue(handoff['Content-Type'].startswith('text/markdown'))
        self.assertEqual(handoff['Access-Control-Allow-Origin'], '*')
        self.assertIn(b'/api/soulslike/data/manifest/', handoff.content)
        self.assertIn(b'ER and ERR starting-class optimizer', handoff.content)
        self.assertIn(b'def optimize_starting_classes', handoff.content)
        self.assertIn(
            b'/api/soulslike/classes/?game=elden_ring', handoff.content,
        )
        self.assertIn(b'Never send it as', handoff.content)
        self.assertIn(b'`class_id`', handoff.content)

        reference_request = self.factory.get(
            '/api/soulslike/data/reference-client/'
        )
        reference = api_sl_data_reference_client(reference_request)
        self.assertEqual(reference.status_code, 200)
        self.assertTrue(reference['Content-Type'].startswith('text/x-python'))
        self.assertIn(b'class CatalogStore', reference.content)
        self.assertIn(b'Only JSON is downloaded', reference.content)

        conditional_request = self.factory.get(
            '/api/soulslike/data/handoff/',
            HTTP_IF_NONE_MATCH=handoff['ETag'],
        )
        conditional = api_sl_data_handoff(conditional_request)
        self.assertEqual(conditional.status_code, 304)

    def test_aow_regulation_bundle_uses_current_sword_arts_exports(self):
        payload, content, revision = _dataset_artifact('aow_regulation')

        self.assertEqual(hashlib.sha256(content).hexdigest(), revision)
        self.assertEqual(payload['dataset'], 'aow_regulation')
        vanilla = payload['games']['elden_ring']
        err = payload['games']['err']
        self.assertEqual(vanilla['regulation_version'], '1.17')
        self.assertEqual(vanilla['sword_arts_source_version'], '1.17')
        self.assertEqual(err['regulation_version'], '2.3.3.2')
        self.assertEqual(err['sword_arts_source_version'], '2.3.3.2')
        self.assertEqual(
            vanilla['ashes']['Cragblade']['fp_costs'],
            [{'input': 'L2', 'cost': 16}],
        )
        self.assertEqual(
            err['ashes']['Cragblade']['fp_costs'],
            [{'input': 'L2', 'cost': 450}],
        )

    def test_download_hash_matches_manifest_and_payload(self):
        manifest_request = self.factory.get('/api/soulslike/data/manifest/')
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            manifest_response = api_sl_data_manifest(manifest_request)
        manifest = json.loads(manifest_response.content)
        revision = manifest['datasets']['bosses_err']['revision']

        request = self.factory.get(
            f'/api/soulslike/data/bosses_err/{revision}/'
        )
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            response = api_sl_data_download(request, 'bosses_err', revision)

        self.assertEqual(hashlib.sha256(response.content).hexdigest(), revision)
        payload = json.loads(response.content)
        self.assertEqual(payload['schema_version'], 1)
        self.assertEqual(payload['mode'], 'err')
        keys = {boss['key'] for boss in payload['bosses']}
        self.assertIn('Margit (Stormveil Castle)', keys)
        self.assertIn(
            'Alabaster Lord (East of the Church of the Plague)', keys
        )
        self.assertIn('immutable', response['Cache-Control'])

    def test_boss_region_change_publishes_a_new_dataset_revision(self):
        request = self.factory.get('/api/soulslike/data/manifest/')
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            before = json.loads(api_sl_data_manifest(request).content)
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_corrected_fake_session,
        ):
            after = json.loads(api_sl_data_manifest(request).content)

        self.assertNotEqual(
            before['datasets']['bosses_err']['revision'],
            after['datasets']['bosses_err']['revision'],
        )

    def test_etag_returns_not_modified(self):
        request = self.factory.get('/api/soulslike/data/manifest/')
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            first = api_sl_data_manifest(request)

        conditional = self.factory.get(
            '/api/soulslike/data/manifest/',
            HTTP_IF_NONE_MATCH=first['ETag'],
        )
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            second = api_sl_data_manifest(conditional)

        self.assertEqual(second.status_code, 304)
        self.assertEqual(second['ETag'], first['ETag'])

    def test_err_calculation_bundle_contains_regulation_inputs(self):
        manifest_request = self.factory.get('/api/soulslike/data/manifest/')
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            manifest_response = api_sl_data_manifest(manifest_request)
        manifest = json.loads(manifest_response.content)
        metadata = manifest['datasets']['err_calculations']

        request = self.factory.get(metadata['url'])
        response = api_sl_data_download(
            request, 'err_calculations', metadata['revision']
        )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['calculation_contract_version'], 1)
        self.assertEqual(payload['regulation_version'], '2.3.3.2')
        self.assertEqual(
            payload['source_archive_sha256'],
            '23e04fbde9abaf085422c5bb7208381ad6a37e1d4e15fc34f7b2e93098b65b4e',
        )
        regulation = payload['payload']
        self.assertGreaterEqual(len(regulation['weapons']), 500)
        self.assertGreaterEqual(len(regulation['armor']), 700)
        self.assertGreaterEqual(len(regulation['magic']), 200)
        self.assertEqual(
            regulation['weapons']['Ruins Greatsword']['Standard']['weight'],
            15.5,
        )
        self.assertEqual(
            regulation['weapons']['Lazuli Glintstone Sword']['Standard']['attack'],
            {'0': 32, '1': 38},
        )
        self.assertIn('vigor_hp', regulation['derived_curves'])
        self.assertEqual(
            regulation['magic']['Meteorite'],
            {
                'regulation_id': 4700,
                'fp_cost': 370,
                'stamina_cost': 330,
                'slots': 2,
                'requirements': {'int': 30, 'fai': 0, 'arc': 0},
            },
        )
        self.assertEqual(
            regulation['armor']["Radahn's Redmane Helm"]['defense']['slash'],
            6.7,
        )
        enkindling = regulation['enkindling']
        self.assertEqual(enkindling['reference_version'], '2.3.3.2')
        self.assertEqual(
            enkindling['rarity_tiers'],
            {'common': 1, 'rare': 2, 'legendary': 3},
        )
        self.assertEqual(
            enkindling['affixes']['Smoldering']['1'],
            {
                'type': 'hp_fp_stamina_mult',
                'hp': 1.02,
                'fp': 1.03,
                'stamina': 1.04,
            },
        )
        self.assertEqual(
            enkindling['affixes']['Astral']['1']['damage_type'],
            'magic',
        )
        viridian = regulation['talismans']['Viridian Amber Medallion']
        self.assertEqual(
            viridian['modifiers'],
            {
                'statFlat': {'endurance': 3},
                'stamina': 1.0099999904632568,
            },
        )
        self.assertEqual(
            regulation['talisman_calculation_contract']['regulation_version'],
            '2.3.3.2',
        )
        self.assertEqual(
            regulation['binding_rune_calculation_contract']['runes'][
                'Leonine Stamina'
            ]['multipliers_by_copies'][2],
            1.0160000324249268,
        )
        self.assertEqual(
            regulation['fortune_calculation_contract']['main_fortunes'][
                'Spellsword'
            ]['statFlat']['mind'],
            6,
        )
        self.assertNotIn(
            'stamina',
            regulation['fortune_calculation_contract']['minor_fortune'],
        )
        stamina = regulation['derived_curves']['endurance_stamina'][35]
        stamina *= viridian['modifiers']['stamina']
        stamina *= regulation['binding_rune_calculation_contract']['runes'][
            'Leonine Stamina'
        ]['multipliers_by_copies'][2]
        stamina *= enkindling['affixes']['Smoldering']['1']['stamina']
        self.assertEqual(math.floor(stamina), 1360)

        # Regression fixture from an in-game ERR 2.3.2.2 character sheet:
        # VIG 44 + Crimson Amber +1, END 30 + three Leonine Stamina
        # runes, and the four-piece Godrick Soldier set.
        crimson = regulation['talismans']['Crimson Amber Medallion +1']
        self.assertEqual(
            math.floor(
                regulation['derived_curves']['vigor_hp'][44]
                * crimson['modifiers']['hp']
            ),
            2834,
        )
        self.assertEqual(
            math.floor(
                regulation['derived_curves']['endurance_stamina'][30]
                * regulation['binding_rune_calculation_contract']['runes'][
                    'Leonine Stamina'
                ]['multipliers_by_copies'][3]
            ),
            1228,
        )
        armor_names = (
            'Godrick Soldier Helm', 'Tree-and-Beast Surcoat',
            'Godrick Soldier Gauntlets', 'Godrick Soldier Greaves',
        )
        self.assertEqual(
            math.ceil(sum(
                regulation['armor'][name]['poise_rate']
                for name in armor_names
            ) * 1000),
            48,
        )
        self.assertEqual(
            hashlib.sha256(response.content).hexdigest(), metadata['sha256']
        )

    def test_vanilla_calculation_bundle_contains_regulation_inputs(self):
        manifest_request = self.factory.get('/api/soulslike/data/manifest/')
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            manifest_response = api_sl_data_manifest(manifest_request)
        manifest = json.loads(manifest_response.content)
        metadata = manifest['datasets']['vanilla_calculations']

        request = self.factory.get(metadata['url'])
        response = api_sl_data_download(
            request, 'vanilla_calculations', metadata['revision']
        )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['calculation_contract_version'], 1)
        self.assertEqual(payload['regulation_version'], '1.17')
        self.assertEqual(
            payload['regulation_sha256'],
            'fb4afd25e70effc9f9523d3aba89b1fb3e08b0800d8efb9a535cab038c5e8bbd',
        )
        self.assertEqual(
            payload['source_archive_sha256'],
            '553f7a6bf4b046b26d69ffd58d4d1e92e348190fcab1b79cc38314088007e1cd',
        )
        regulation = payload['payload']
        self.assertEqual(regulation['regulation_version'], '1.17')
        self.assertEqual(len(regulation['classes']), 12)
        self.assertIn('Idus Knight', {row['name'] for row in regulation['classes']})
        self.assertEqual(len(regulation['magic']), 245)
        self.assertEqual(len(regulation['weapons']), 480)
        self.assertEqual(
            sum(len(value) for value in regulation['weapons'].values()),
            3216,
        )
        carian = regulation['weapons']['Carian Sorcery Sword']['Standard']
        self.assertEqual(carian['regulation_id'], 2530000)
        self.assertEqual(carian['aec_id'], 20010800)
        self.assertEqual(carian['attack'], {'0': 38, '1': 69})
        self.assertEqual(
            regulation['aec']['20010800']['0'],
            {'str': True, 'dex': True, 'int': True},
        )
        self.assertEqual(
            regulation['derived_curves']['vigor_hp'][10], 414
        )
        self.assertEqual(
            regulation['talismans']['Viridian Amber Medallion'][
                'modifiers'
            ],
            {'stamina': 1.11},
        )
        self.assertEqual(
            regulation['talismans']['Ritual Sword Talisman']['modifiers'],
            {},
        )
        self.assertEqual(
            regulation['talismans']['Blue Dancer Charm']['modifiers'],
            {'physicalEquipScaling': 'vanilla_blue_dancer'},
        )
        self.assertEqual(
            regulation['crystal_tears']['Winged Crystal Tear']['modifiers'],
            {'eqload': 4.5},
        )
        self.assertEqual(
            regulation['calculation_scope'],
            'deterministic_build_state_only',
        )
        self.assertEqual(
            hashlib.sha256(response.content).hexdigest(), metadata['sha256']
        )

    def test_err_map_bundle_is_err_only_and_preserves_unresolved_ids(self):
        artifact = __import__(
            'app.questlog_web.views_soulslike_data', fromlist=['_dataset_artifact']
        )._dataset_artifact('err_maps')
        self.assertIsNotNone(artifact)
        metadata, content, digest = artifact
        payload = json.loads(content)
        self.assertEqual(metadata['dataset'], 'err_maps')
        self.assertEqual(payload['game'], 'err')
        self.assertEqual(payload['regulation_version'], '2.3.2.2')
        self.assertEqual(payload['map_count'], 964)
        self.assertEqual(payload['entity_counts']['treasures'], 4112)
        self.assertEqual(payload['entity_counts']['characters'], 29128)
        self.assertEqual(
            payload['resolution_status']['vanilla_maps'], 'not supplied'
        )
        self.assertEqual(hashlib.sha256(content).hexdigest(), digest)

    def test_boss_combat_bundle_is_content_addressed_and_version_pinned(self):
        artifact = __import__(
            'app.questlog_web.views_soulslike_data', fromlist=['_dataset_artifact']
        )._dataset_artifact('boss_combat')
        self.assertIsNotNone(artifact)
        metadata, content, digest = artifact
        payload = json.loads(content)
        self.assertEqual(metadata['dataset'], 'boss_combat')
        self.assertEqual(payload['games']['elden_ring']['regulation_version'], '1.17')
        self.assertEqual(payload['games']['err']['regulation_version'], '2.3.3.2')
        self.assertGreaterEqual(len(payload['games']['elden_ring']['bosses']), 180)
        self.assertGreaterEqual(len(payload['games']['err']['bosses']), 150)
        self.assertEqual(hashlib.sha256(content).hexdigest(), digest)

    def test_stale_revision_is_rejected(self):
        request = self.factory.get('/api/soulslike/data/bosses_err/stale/')
        with patch(
            'app.questlog_web.views_soulslike_data.get_db_session',
            side_effect=_fake_session,
        ):
            response = api_sl_data_download(
                request, 'bosses_err', 'stale'
            )

        self.assertEqual(response.status_code, 404)
        self.assertIn('manifest_url', json.loads(response.content))
        self.assertEqual(response['Access-Control-Allow-Origin'], '*')
        self.assertEqual(response['Cache-Control'], 'no-store')
