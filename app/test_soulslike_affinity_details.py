import json
from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_pages import (
    _soulslike_aow_regulation,
    _with_aow_regulation,
)


class SoulslikeAffinityDetailTests(SimpleTestCase):
    def test_regulation_aow_is_explicitly_transferable(self):
        values = _soulslike_aow_regulation()['games']['err']['ashes'][
            'Cragblade'
        ]
        item = _with_aow_regulation(
            {'name': 'Cragblade', 'is_unique_skill': False}, values,
        )

        self.assertFalse(item['is_unique_skill'])
        self.assertEqual(item['transferability'], 'Transferable Ash of War')
        self.assertIn('Gravitational', item['allowed_affinities'])
        self.assertNotIn('Whip', item['compatible_weapon_types'])
        self.assertTrue(item['regulation_verified'])

    def test_er_and_err_affinity_compatibility_stays_isolated(self):
        games = _soulslike_aow_regulation()['games']
        vanilla = games['elden_ring']['ashes']['Cragblade']
        reforged = games['err']['ashes']['Cragblade']

        self.assertEqual(vanilla['affinity'], 'Heavy')
        self.assertNotIn('Gravitational', vanilla['allowed_affinities'])
        self.assertEqual(reforged['affinity'], 'Gravitational')
        self.assertIn('Gravitational', reforged['allowed_affinities'])

    def test_affinity_page_has_clickable_deep_linked_aow_details(self):
        source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/soulslike_database.html'
        ).read_text(encoding='utf-8')

        self.assertIn('data-affinity-detail=', source)
        self.assertIn("query.set('selected_affinity', item.name)", source)
        self.assertIn('compatible_weapon_types', source)
        self.assertIn('Exact compatible weapons', source)
        self.assertIn('can_equip_standard_aow', source)
        self.assertIn('can_equip_legendary_enkindled_aow', source)
        self.assertIn('available_affinities', source)
        self.assertIn('allowed_affinities', source)
        self.assertIn('fp_costs', source)
        self.assertIn('Transferable Ash of War', source)
        self.assertIn('Unique / weapon-locked skill', source)
        self.assertIn('EquipParamGem', source)
        self.assertIn('SwordArtsParam', source)
