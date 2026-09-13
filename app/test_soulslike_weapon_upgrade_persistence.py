from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).parent
BUILDER = ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html'
VIEWS = ROOT / 'questlog_web/views_pages.py'
HISTORY = ROOT / 'questlog_web/soulslike_build_history.py'
SCHEMA = ROOT / 'management/commands/ensure_soulslike_weapon_upgrades.py'


class SoulslikeWeaponUpgradePersistenceTests(SimpleTestCase):
    def test_web_builder_saves_and_restores_each_weapon_upgrade(self):
        source = BUILDER.read_text(encoding='utf-8')
        self.assertIn('weapon_upgrade_levels: Object.fromEntries(', source)
        self.assertIn("d.weapon_upgrade_levels?.[slot]", source)
        self.assertIn('BUILD.slots[slot].upgradeLevel = savedUpgrade', source)

    def test_web_and_desktop_apis_persist_upgrade_json(self):
        source = VIEWS.read_text(encoding='utf-8')
        self.assertGreaterEqual(source.count('weapon_upgrade_levels=:weapon_upgrades'), 2)
        self.assertGreaterEqual(source.count("'weapon_upgrade_levels': upgrade_levels"), 2)
        self.assertIn("_sanitize_weapon_upgrade_levels(data)", source)

    def test_history_keeps_upgrade_levels(self):
        source = HISTORY.read_text(encoding='utf-8')
        self.assertIn("row.get('weapon_upgrade_levels')", source)
        self.assertIn("f'{label} upgrade'", source)

    def test_schema_updates_both_legacy_build_tables(self):
        source = SCHEMA.read_text(encoding='utf-8')
        self.assertIn("('sl_er_builds', 'sl_err_builds')", source)
        self.assertIn('ADD COLUMN weapon_upgrade_levels TEXT NULL', source)
