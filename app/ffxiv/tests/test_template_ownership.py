from pathlib import Path

from django.template.loader import get_template
from django.contrib.staticfiles import finders
from django.test import SimpleTestCase


class FfxivTemplateOwnershipTests(SimpleTestCase):
    def test_ffxiv_templates_are_owned_and_loadable(self):
        app_root = Path("app/ffxiv/templates")
        templates = sorted(app_root.rglob("*.html"))
        self.assertEqual(len(templates), 19)
        for path in templates:
            template_name = path.relative_to(app_root).as_posix()
            with self.subTest(template=template_name):
                get_template(template_name)

    def test_legacy_template_trees_have_no_ffxiv_templates(self):
        legacy_roots = (
            Path("app/templates"),
            Path("app/questlog_web/templates"),
        )
        for root in legacy_roots:
            self.assertEqual(list(root.rglob("*ffxiv*.html")), [])

    def test_ffxiv_static_assets_are_owned_by_the_app(self):
        app_root = Path("app/ffxiv/static")
        assets = sorted(path for path in app_root.rglob("*") if path.is_file())
        self.assertEqual(len(assets), 9)
        for path in assets:
            static_name = path.relative_to(app_root).as_posix()
            with self.subTest(static=static_name):
                self.assertEqual(
                    Path(finders.find(static_name)).resolve(),
                    path.resolve(),
                )

    def test_legacy_static_tree_has_no_ffxiv_assets(self):
        legacy_root = Path("app/static")
        self.assertEqual(list(legacy_root.rglob("ffxiv*.json")), [])
        self.assertEqual(list(legacy_root.rglob("ffxiv*.png")), [])
