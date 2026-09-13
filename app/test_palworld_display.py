from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_pages import (
    _palworld_display_name,
    _palworld_display_passive,
)


class PalworldDisplayTests(SimpleTestCase):
    def test_species_internal_separators_are_not_exposed(self):
        self.assertEqual(_palworld_display_name('FireKirin_Dark'), ('Fire Kirin Dark', False))
        self.assertEqual(_palworld_display_name('BOSS_IceHorse_Dark'), ('Ice Horse Dark', True))

    def test_common_passive_identifiers_are_humanized(self):
        cases = {
            'CoolTimeReduction_Up_2': 'Cooldown Reduction Level 2',
            'PAL_AllAttack_up2': 'Attack Level 2',
            'MoveSpeed_up_1': 'Movement Speed Level 1',
            'ElementBoost_Dark_1_PAL': 'Dark Damage Level 1',
            'ElementResist_Normal_1_PAL': 'Neutral Damage Reduction Level 1',
            'MutationPal_Immortal': 'Immortal',
            'PAL_CorporateSlave': 'Corporate Slave',
        }
        for raw_value, expected in cases.items():
            with self.subTest(raw_value=raw_value):
                self.assertEqual(_palworld_display_passive(raw_value), expected)

    def test_new_passive_identifiers_never_show_raw_separators(self):
        label = _palworld_display_passive('WorldTree_MoveSpeed-up_3')

        self.assertNotIn('_', label)
        self.assertNotIn('-', label)
        self.assertEqual(label, 'World Tree Move Speed Level 3')

    def test_live_status_matches_the_configured_game_name(self):
        app_root = Path(__file__).resolve().parent / 'questlog_web'
        template = (
            app_root / 'templates' / 'questlog_web' / 'survival_palworld.html'
        ).read_text(encoding='utf-8')
        views = (app_root / 'views_pages.py').read_text(encoding='utf-8')

        self.assertIn("'name': db_game.display_name", views)
        self.assertIn('const identifiers = [item.id, item.name].map', template)
        self.assertIn("value.includes('palquest')", template)
