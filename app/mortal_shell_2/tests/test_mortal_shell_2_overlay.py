from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_soulslike import (
    _cached_ms2_overlay_context,
    _recent_defeated_bosses,
)


OVERLAY = (
    Path(__file__).resolve().parents[2]
    / 'questlog_web/templates/questlog_web/sl_overlay_combined.html'
)


class MortalShell2OverlayTests(SimpleTestCase):
    def test_combined_overlay_switches_to_ms2_loadout_and_matchup(self):
        source = OVERLAY.read_text(encoding='utf-8')

        self.assertIn("d.overlay_profile === 'mortal_shell_2'", source)
        self.assertIn('id="ms2-build-section"', source)
        self.assertIn('id="ms2-matchup-section"', source)
        self.assertIn("rageSection.classList.add('section-hidden')", source)
        self.assertIn("ms2Cell('Boss max HP'", source)
        self.assertIn("ms2Cell('Poise'", source)
        self.assertIn("ms2Cell('Break resistance'", source)
        self.assertIn("ms2Cell('Weakness'", source)
        self.assertIn('Last 3 Bosses Defeated', source)
        self.assertIn('d.recent_bosses.slice(0,3)', source)
        self.assertIn(
            'buildSection.parentNode.insertBefore(bossSection, buildSection)',
            source,
        )

    def test_recent_bosses_rotate_by_clear_sequence(self):
        bosses = [
            {'key': 'one', 'name': 'One', 'defeated': True,
             'display_order': 1, 'defeated_at': 100},
            {'key': 'two', 'name': 'Two', 'defeated': True,
             'display_order': 2, 'defeated_at': 200},
            {'key': 'three', 'name': 'Three', 'defeated': True,
             'display_order': 3, 'defeated_at': 300},
            {'key': 'four', 'name': 'Four', 'defeated': True,
             'display_order': 4, 'defeated_at': 400},
            {'key': 'alive', 'name': 'Alive', 'defeated': False,
             'display_order': 5, 'defeated_at': 500},
        ]

        self.assertEqual(
            [row['name'] for row in _recent_defeated_bosses(bosses)],
            ['Four', 'Three', 'Two'],
        )

    def test_ms2_overlay_context_uses_saved_build_and_focused_boss(self):
        from app.mortal_shell_2.mortal_shell_2_releases import (
            mortal_shell_2_boss_registry,
        )

        boss = next(
            row for row in mortal_shell_2_boss_registry()
            if row.get('combat_profile_available')
        )
        payload = (
            '{"name":"Overlay build","character_level":1,'
            '"primary_weapon_id":"axe-and-dagger",'
            '"primary_weapon_level":1}'
        )
        context = _cached_ms2_overlay_context(payload, boss['key'])

        self.assertEqual(context['game_label'], 'Mortal Shell II')
        self.assertEqual(context['build']['level'], 1)
        self.assertIn('Axe', context['build']['primary'])
        self.assertEqual(context['boss']['name'], boss['name'])
        self.assertNotEqual(context['boss']['health'], ' - ')
