"""Source-backed combat promotion tests, not just release-label assertions."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web import err_combat_release as current
from app.questlog_web.er_err_regulation_release import (
    category_payload, boss_missing_v2_release, boss_missing_v2_receipt,
)
from app.questlog_web.soulslike_database_release import (
    _err_builder_regulation, _vanilla_builder_regulation, _soulslike_boss_combat,
    _soulslike_stance_moves, _soulslike_aow_regulation,
)


class Err2381CombatTests(SimpleTestCase):
    def test_all_current_categories_are_hash_pinned_and_complete(self):
        self.assertEqual(len(current.categories()), 32)
        for category in current.categories():
            payload = category_payload('err', category)
            self.assertEqual(payload['version'], '2.3.8.1')
            self.assertEqual(payload['row_count'], len(payload['rows']))
        self.assertEqual(category_payload('er', 'weapon')['version'], '1.17.3')

    def test_fated_scaling_and_attack_are_the_current_source_values(self):
        regulation = _err_builder_regulation()
        by_id = {r['id']: r['fields'] for r in category_payload('err', 'weapon')['rows']}
        expected_ids = {2042300, 8062300, 15012300}
        found = set()
        for variants in regulation['weapons'].values():
            for variant in variants.values():
                if not isinstance(variant, dict) or variant.get('regulation_id') not in expected_ids:
                    continue
                fields = by_id[variant['regulation_id']]
                found.add(variant['regulation_id'])
                self.assertEqual(variant['attack'].get('0', 0), fields['attackBasePhysics'])
                self.assertEqual(variant['attack'].get('4', 0), fields['attackBaseDark'])
                self.assertEqual(variant['scaling'].get('str', 0), fields['correctStrength']/100)
                self.assertEqual(variant['calc_correct_graph_ids'].get('0', 0), fields['correctType_Physics'])
        self.assertEqual(found, expected_ids)

    def test_live_builder_and_server_analysis_use_identical_numeric_weapons(self):
        from app.questlog_web.views_pages import _err_builder_regulation as live_builder
        left, right = live_builder(), _err_builder_regulation()
        self.assertEqual(left['regulation_version'], '2.3.8.1')
        self.assertEqual(left['weapons'], right['weapons'])
        self.assertEqual(left['enkindling_damage_proc_contract']['regulation_version'], '2.3.8.1')
        self.assertEqual(left['regulation_archive_sha256'], current.ARCHIVE_SHA256)

    def test_every_weapon_requirement_and_base_attack_matches_current_rows(self):
        regulation = _err_builder_regulation()
        source = {r['id']: r['fields'] for r in category_payload('err', 'weapon')['rows']}
        for name, variants in regulation['weapons'].items():
            for affinity, variant in variants.items():
                if not isinstance(variant, dict) or 'regulation_id' not in variant:
                    continue
                fields = source[variant['regulation_id']]
                self.assertEqual(variant['weight'], round(fields['weight'], 3), (name, affinity))
                for key, field in (('0','attackBasePhysics'),('1','attackBaseMagic'),
                                   ('2','attackBaseFire'),('3','attackBaseThunder'),('4','attackBaseDark')):
                    self.assertEqual(variant['attack'].get(key,0), fields[field], (name, affinity, field))

    def test_fallingstar_hp_uses_current_base_and_exact_verified_multiplier(self):
        profiles = _soulslike_boss_combat()['games']['err']['bosses']
        for row in boss_missing_v2_release()['final_encounter_hp.json']:
            if row['game'] != 'err' or not any(c.get('npc_param_id') == 46801944 for c in row['components']):
                continue
            profile = profiles[row['boss_key']]
            self.assertEqual(profile['hp'], 3767)
            self.assertEqual(profile['encounter_effective_hp'], 6780)
            self.assertEqual(profile['area_scaling']['area_scaled_hp'], 6780)
            self.assertEqual(profile['encounter_hp_verification']['game_version'], '2.3.8.1')

    def test_historical_boss_receipt_stays_immutable_not_relabelled(self):
        self.assertEqual(boss_missing_v2_receipt()['versions']['err'], '2.3.7.1')
        self.assertEqual(_soulslike_boss_combat()['games']['err']['regulation_version'], '2.3.8.1')
        self.assertEqual(_vanilla_builder_regulation()['regulation_version'], '1.17.3')

    def test_sword_art_cost_updated_in_both_site_loaders(self):
        from app.questlog_web.views_pages import _soulslike_aow_regulation as live_aow
        for loader in (_soulslike_aow_regulation, live_aow):
            row = loader()['games']['err']['ashes']['Raptor of the Mists']
            self.assertEqual(row['sword_arts_id'], 802)
            self.assertEqual(row['fp_cost'], 600)
            self.assertEqual(row['fp_costs'][0]['cost'], 600)

    def test_spell_stance_routing_was_rebuilt_not_just_relabelled(self):
        magic = next(r for r in category_payload('err', 'magic')['rows'] if r['id'] == 5910)
        self.assertEqual(magic['fields']['refId1'], 10591000)
        stance = _soulslike_stance_moves()['games']['err']
        self.assertEqual(stance['calculation_release'], '2.3.8.1')
        self.assertTrue(stance['spells']['5910']['modes'])
        self.assertEqual(stance['spells']['5910']['modes'][0]['contacts'][0]['source_id'], 64010)

    def test_enkindling_proc_values_verified_against_current_attack_rows(self):
        rows = {r['id']:r['fields'] for r in category_payload('err','atk_pc')['rows']}
        for proc in current.artifact('enkindling_procs')['resolved_bonus_damage_procs']:
            evidence = proc['evidence']
            self.assertEqual(evidence['atk_param_value'], rows[evidence['atk_param_pc_id']][evidence['atk_param_field']])

    def test_changed_effect_cannot_silently_carry_forward(self):
        with self.assertRaises(RuntimeError):
            current.verify_effect_contract({'source_sp_effect_id':4010})
        with self.assertRaises(ValueError):
            current.artifact('../weapon')

    def test_bulwark_changed_attack_drawback_is_not_lost(self):
        contract = _err_builder_regulation()['fortune_calculation_contract']
        self.assertEqual(contract['main_fortunes']['Bulwark']['attackPve'],
                         {str(i):0.95 for i in range(5)})
        self.assertEqual(contract['main_fortunes']['Bulwark']['attackPvp'],
                         {str(i):0.95 for i in range(5)})
        self.assertEqual(contract['main_fortunes']['Bulwark']['statFlat']['endurance'],6)

    def test_immutable_artifact_corruption_fails_closed(self):
        with patch.object(Path, 'read_bytes', return_value=b'corrupt'):
            with self.assertRaises(RuntimeError):
                current.artifact.__wrapped__('builder')

    def test_goods_cost_and_shop_price_delta_reaches_catalog(self):
        from app.questlog_web.views_er_err_catalog import catalog_rows
        rows = catalog_rows('err', 'goods')
        goods = {r.get('id',r.get('regulation_id')): r for r in rows}
        self.assertEqual(goods[3010]['fp_cost'], 400)
        self.assertEqual(goods[3011]['fp_cost'], 700)
        shops = [a for r in rows for a in r.get('acquisitions',()) if a.get('source_id') in range(102260,102265)]
        self.assertTrue(shops)
        self.assertTrue(all(a['price'] == 2000 for a in shops))
