from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).parent
BUILDER = ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html'
VIEWS = ROOT / 'questlog_web/views_pages.py'
HISTORY = ROOT / 'questlog_web/soulslike_build_history.py'
SCHEMA = ROOT / 'management/commands/ensure_soulslike_level_override.py'
CLASS_SYNC = ROOT / 'management/commands/sync_soulslike_regulation_classes.py'


class SoulslikeLevelOverrideTests(SimpleTestCase):
    def test_legacy_saved_level_is_not_implicitly_an_override(self):
        source = BUILDER.read_text(encoding='utf-8')
        self.assertIn(
            'BUILD.level_override_enabled = savedOverrideEnabled && '
            'Number.isFinite(savedLevel)',
            source,
        )
        self.assertIn(
            'const savedLevelOffset = BUILD.level_override_enabled &&',
            source,
        )

    def test_override_intent_round_trips_through_all_build_apis(self):
        source = VIEWS.read_text(encoding='utf-8')
        self.assertGreaterEqual(
            source.count(
                'total_level=:level, level_override_enabled=:level_override'
            ),
            2,
        )
        self.assertGreaterEqual(
            source.count("'level_override_enabled': bool(row.get("),
            2,
        )
        history = HISTORY.read_text(encoding='utf-8')
        self.assertIn(
            "'level_override_enabled': bool(row.get('level_override_enabled'))",
            history,
        )

    def test_schema_defaults_existing_er_and_err_builds_to_derived_level(self):
        source = SCHEMA.read_text(encoding='utf-8')
        self.assertIn("('sl_er_builds', 'sl_err_builds')", source)
        self.assertIn(
            'level_override_enabled TINYINT(1) NOT NULL DEFAULT 0',
            source,
        )

    def test_class_catalog_sync_uses_both_active_regulation_exports(self):
        source = CLASS_SYNC.read_text(encoding='utf-8')
        self.assertIn("('err', _err_builder_regulation())", source)
        self.assertIn("('elden_ring', _vanilla_builder_regulation())", source)
        self.assertIn('UPDATE sl_classes SET', source)
