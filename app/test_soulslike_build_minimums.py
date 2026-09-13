from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web.views_pages import (
    _sl_starting_stat_violations,
    _sl_validate_build_starting_stats,
)


ROOT = Path(__file__).parent
TEMPLATE = (
    ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html'
)
VIEWS = ROOT / 'questlog_web/views_pages.py'


class SoulslikeBuildMinimumTests(SimpleTestCase):
    @staticmethod
    def _vagabond_profile():
        return {
            'name': 'Vagabond',
            'level': 9,
            'vigor': 15,
            'mind': 10,
            'endurance': 11,
            'strength': 14,
            'dexterity': 13,
            'intelligence': 9,
            'faith': 9,
            'arcane': 7,
        }

    def test_starting_stat_violations_are_reported_per_attribute(self):
        class_profile = self._vagabond_profile()
        submitted = {
            'vigor': 14,
            'mind': 10,
            'endurance': 11,
            'strength': 12,
            'dexterity': 13,
            'intelligence': 9,
            'faith': 9,
            'arcane': 7,
        }

        self.assertEqual(
            _sl_starting_stat_violations(submitted, class_profile),
            {
                'vigor': {'submitted': 14, 'minimum': 15},
                'strength': {'submitted': 12, 'minimum': 14},
            },
        )

    @patch(
        'app.questlog_web.views_pages._sl_class_minimum_profile'
    )
    def test_server_validation_rejects_a_crafted_below_minimum_save(
        self,
        minimum_profile,
    ):
        minimum_profile.return_value = self._vagabond_profile()
        submitted = {
            key: value
            for key, value in self._vagabond_profile().items()
            if key not in ('name', 'level')
        }
        submitted['vigor'] = 1

        response = _sl_validate_build_starting_stats(
            object(), 'elden_ring', 1, submitted
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b'cannot go below their starting stats', response.content)
        self.assertIn(b'"minimum": 15', response.content)

    @patch(
        'app.questlog_web.views_pages._sl_class_minimum_profile'
    )
    def test_server_validation_accepts_the_exact_starting_stats(
        self,
        minimum_profile,
    ):
        minimum_profile.return_value = self._vagabond_profile()
        submitted = {
            key: value
            for key, value in self._vagabond_profile().items()
            if key not in ('name', 'level')
        }

        self.assertIsNone(
            _sl_validate_build_starting_stats(
                object(), 'elden_ring', 1, submitted
            )
        )

    def test_builder_inputs_and_preview_enforce_selected_class_floor(self):
        source = TEMPLATE.read_text(encoding='utf-8')

        self.assertIn('min="1" max="99" value="10"', source)
        self.assertIn('el.min = c[k];', source)
        self.assertIn('function minimumDisplayedStat(stat)', source)
        self.assertIn('input.min = minimumDisplayedStat(stat);', source)
        self.assertIn('displayedVal = Math.max(displayedMinimum, displayedVal);', source)

    def test_web_and_desktop_save_paths_reject_stats_below_class_floor(self):
        source = VIEWS.read_text(encoding='utf-8')
        web = source[
            source.index('def api_sl_builds(request):'):
            source.index('def api_sl_build_history(', source.index(
                'def api_sl_builds(request):'
            ))
        ]
        desktop = source[source.index('def api_sl_builds_desktop(request):'):]

        self.assertIn('_sl_validate_build_starting_stats(', web)
        self.assertIn('_sl_validate_build_starting_stats(', desktop)
        self.assertIn("WHERE id=:class_id AND game=:game", source)
        self.assertIn('if selected_class_id:', web)
        self.assertIn('if selected_class_id:', desktop)
        self.assertNotIn('A class must be selected before saving a build', source)
