from pathlib import Path

from django.test import SimpleTestCase


class ExtractedBuilderImportTests(SimpleTestCase):
    def test_extracted_builders_import_shared_journey_context(self):
        repository = Path(__file__).resolve().parent
        for relative_path in (
            'crimson_desert/views.py',
            'dragons_dogma_2/views.py',
            'remnant_2/views.py',
        ):
            source = (repository / relative_path).read_text(encoding='utf-8')
            with self.subTest(module=relative_path):
                self.assertIn(
                    'from app.questlog_web.views_soulslike import '
                    'builder_journey_context',
                    source,
                )
                self.assertNotIn(
                    'from .views_soulslike import builder_journey_context',
                    source,
                )
