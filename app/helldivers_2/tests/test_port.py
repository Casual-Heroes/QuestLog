from pathlib import Path

from django.test import SimpleTestCase
from django.urls import reverse

from app.helldivers_2.catalog import (
    gear_choices,
    load_catalog,
    module_ids,
)
from app.helldivers_2.views import _bounded_int, _gear_payload


class HelldiversPortTests(SimpleTestCase):
    def test_supplied_catalog_is_complete(self):
        catalog = load_catalog()
        self.assertEqual(catalog["provenance"], "Drecq - observant-hell-diver-deck.zip")
        self.assertEqual(len(catalog["armor"]), 110)
        self.assertEqual(len(catalog["helmets"]), 111)
        self.assertEqual(len(catalog["weapons"]), 115)
        self.assertEqual(len(catalog["throwables"]), 22)
        self.assertEqual(len(catalog["capes"]), 98)
        self.assertEqual(len(module_ids()), 30)
        self.assertTrue(all(row.get("image") for row in catalog["weapons"]))

    def test_untrusted_gear_must_match_the_vendored_catalog(self):
        form = {field: "" for field in gear_choices()}
        form["primary"] = "not-a-real-weapon"
        with self.assertRaisesMessage(ValueError, "Invalid primary selection"):
            _gear_payload(form)

    def test_numeric_fields_are_bounded(self):
        self.assertEqual(_bounded_int({"level": "-5"}, "level", 1, 150, 1), 1)
        self.assertEqual(_bounded_int({"level": "999"}, "level", 1, 150, 1), 150)
        self.assertEqual(_bounded_int({"level": "bad"}, "level", 1, 150, 7), 7)

    def test_every_remaining_port_route_is_registered(self):
        expected = {
            "questlog_web_helldivers_2_builder": "/helldivers-2/builder/",
            "questlog_web_helldivers_2_armory": "/helldivers-2/armory/",
            "questlog_web_helldivers_2_destroyer": "/helldivers-2/destroyer/",
            "questlog_web_helldivers_2_war_records": "/helldivers-2/war-records/",
            "questlog_web_helldivers_2_embed": "/helldivers-2/embed/",
        }
        for route_name, path in expected.items():
            self.assertEqual(reverse(route_name), path)

    def test_write_templates_use_csrf_and_preserve_attribution(self):
        template_root = Path("app/helldivers_2/templates/helldivers_2")
        for name in (
            "builder.html",
            "destroyer.html",
            "war_records.html",
        ):
            source = (template_root / name).read_text(encoding="utf-8")
            self.assertIn("{% csrf_token %}", source)
        shell = (template_root / "shell.html").read_text(encoding="utf-8")
        self.assertIn("questlog_web_public_profile' 'Drecq'", shell)
        self.assertIn("13th-heavy-infantry-division", shell)
        self.assertIn("'casual-heroes'", shell)

    def test_feature_files_live_under_the_first_class_app(self):
        app_root = Path("app/helldivers_2")
        self.assertTrue((app_root / "urls.py").is_file())
        self.assertTrue((app_root / "views.py").is_file())
        self.assertTrue((app_root / "models.py").is_file())
        self.assertTrue((app_root / "service.py").is_file())
        self.assertFalse(Path("app/questlog_web/views_helldivers_2.py").exists())

    def test_embed_generator_preserves_supplied_sections(self):
        source = Path(
            "app/helldivers_2/templates/helldivers_2/embed.html"
        ).read_text(encoding="utf-8")
        self.assertIn("navigator.clipboard.writeText", source)
        self.assertIn("questlog_web_helldivers_2_command", source)
        self.assertIn("questlog_web_helldivers_2_armory", source)
        self.assertIn("questlog_web_helldivers_2_builder", source)
        self.assertIn("questlog_web_helldivers_2_destroyer", source)
        self.assertNotIn("External Embeds Locked", source)
