from pathlib import Path

from django.template.loader import get_template
from django.test import SimpleTestCase


class FluxerTemplateOwnershipTests(SimpleTestCase):
    def test_all_explicit_fluxer_templates_are_owned_and_loadable(self):
        root = Path("app/fluxer_guild/templates/questlog_web")
        templates = sorted(root.rglob("*fluxer*.html"))
        templates.append(root / "bot_dashboard.html")
        self.assertEqual(len(templates), 46)
        for path in templates:
            template_name = "questlog_web/" + path.relative_to(root).as_posix()
            with self.subTest(template=template_name):
                get_template(template_name)

    def test_legacy_template_tree_has_no_explicit_fluxer_files(self):
        legacy = Path("app/questlog_web/templates/questlog_web")
        self.assertEqual(list(legacy.rglob("*fluxer*.html")), [])
        self.assertFalse((legacy / "bot_dashboard.html").exists())
