from pathlib import Path

from django.core.management import get_commands
from django.template.loader import get_template
from django.test import SimpleTestCase
from django.urls import resolve, reverse

from app.elden_ring.catalogs import CATALOG_ROOT, catalog_root
from app.elden_ring.views import elden_ring_home


class EldenRingOwnershipTests(SimpleTestCase):
    def test_public_route_names_and_paths_are_preserved(self):
        expected = {
            "questlog_web_soulslike_elden_ring": "/soulslike/elden-ring/",
            "questlog_web_database_elden_ring": "/soulslike/database/elden-ring/",
            "questlog_web_er_spell_detail": "/soulslike/database/elden-ring/spells/1/",
            "questlog_web_er_map": "/soulslike/database/elden-ring/map/",
        }
        for route_name, path in expected.items():
            with self.subTest(route_name=route_name):
                kwargs = {"spell_id": 1} if route_name == "questlog_web_er_spell_detail" else {}
                self.assertEqual(reverse(route_name, kwargs=kwargs), path)

        self.assertIs(resolve("/soulslike/elden-ring/").func, elden_ring_home)

    def test_vanilla_catalogs_live_with_the_app(self):
        self.assertEqual(catalog_root("elden_ring"), CATALOG_ROOT)
        for entity_type in ("goods", "locations", "npcs", "quests"):
            with self.subTest(entity_type=entity_type):
                self.assertTrue(
                    (CATALOG_ROOT / f"elden_ring_{entity_type}.json").is_file()
                )

    def test_vanilla_template_entry_point_is_loadable(self):
        template = get_template("elden_ring/home.html")
        self.assertIn(
            str(Path("app/elden_ring/templates/elden_ring/home.html")),
            template.origin.name,
        )
        spell_template = get_template("elden_ring/spell_detail.html")
        self.assertIn(
            str(Path("app/elden_ring/templates/elden_ring/spell_detail.html")),
            spell_template.origin.name,
        )

    def test_vanilla_management_commands_are_owned_by_the_app(self):
        commands = get_commands()
        self.assertEqual(
            commands["ensure_soulslike_vanilla_117_catalog"],
            "app.elden_ring",
        )
        self.assertEqual(
            commands["sync_elden_ring_1_17_classes"],
            "app.elden_ring",
        )
