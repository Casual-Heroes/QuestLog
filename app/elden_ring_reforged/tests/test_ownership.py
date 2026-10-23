from pathlib import Path

from django.core.management import get_commands
from django.template.loader import get_template
from django.test import SimpleTestCase
from django.urls import resolve, reverse

from app.elden_ring_reforged.data_paths import CATALOG_ROOT, DATA_ROOT
from app.elden_ring_reforged.views import err_home


class EldenRingReforgedOwnershipTests(SimpleTestCase):
    def test_public_route_names_and_paths_are_preserved(self):
        expected = {
            "questlog_web_soulslike_err": (
                "/soulslike/err/", {}
            ),
            "questlog_web_database_err": (
                "/soulslike/database/elden-ring-reforged/", {}
            ),
            "questlog_web_err_spell_detail": (
                "/soulslike/database/elden-ring-reforged/spells/10001/",
                {"spell_id": 10001},
            ),
            "questlog_web_err_map": (
                "/soulslike/database/elden-ring-reforged/map/", {}
            ),
            "api_sl_err_difficulty_challenges": (
                "/api/soulslike/err/difficulty-challenges/", {}
            ),
        }
        for route_name, (path, kwargs) in expected.items():
            with self.subTest(route_name=route_name):
                self.assertEqual(reverse(route_name, kwargs=kwargs), path)

        self.assertIs(resolve("/soulslike/err/").func, err_home)

    def test_reforged_data_lives_with_the_app(self):
        for entity_type in ("goods", "locations", "npcs", "quests"):
            with self.subTest(entity_type=entity_type):
                self.assertTrue((CATALOG_ROOT / f"err_{entity_type}.json").is_file())
        self.assertTrue(
            (DATA_ROOT / "err_builder_regulation_v2_3_6_3.json").is_file()
        )
        self.assertTrue(
            (DATA_ROOT / "err_difficulty_challenges_v2_3_5_0.json").is_file()
        )

    def test_reforged_template_entry_points_are_loadable(self):
        for template_name, relative_path in (
            (
                "elden_ring_reforged/home.html",
                "app/elden_ring_reforged/templates/elden_ring_reforged/home.html",
            ),
            (
                "elden_ring_reforged/spell_detail.html",
                "app/elden_ring_reforged/templates/elden_ring_reforged/spell_detail.html",
            ),
        ):
            with self.subTest(template=template_name):
                template = get_template(template_name)
                self.assertIn(str(Path(relative_path)), template.origin.name)

    def test_reforged_management_commands_are_owned_by_the_app(self):
        commands = get_commands()
        for command in (
            "scan_err_player_style_bosses",
            "sync_err_black_cradle_catalog",
            "sync_err_boss_regions_from_regulation",
            "sync_err_starting_weapons",
        ):
            with self.subTest(command=command):
                self.assertEqual(commands[command], "app.elden_ring_reforged")
