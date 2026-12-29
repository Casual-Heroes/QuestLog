"""Offline checks for profile and archived rich-text boundaries."""

from pathlib import Path
from unittest import TestCase

from .html_cleaning import clean_build_text, clean_creator_bio, render_creator_bio


class HtmlCleaningTests(TestCase):
    def test_creator_plain_text(self):
        self.assertEqual(clean_creator_bio("<b>Zoë</b> &amp; Kit\n猫<!--hide-->"), "Zoë &amp; Kit\n猫")
        self.assertEqual(clean_creator_bio("hello <em>world"), "hello world")
        self.assertEqual(clean_creator_bio("hello@example.org"), "hello@example.org")

    def test_legacy_bio_is_text_except_line_breaks(self):
        self.assertEqual(render_creator_bio("One\nTwo"), "One<br>Two")
        self.assertEqual(render_creator_bio("<b>me</b>"), "&lt;b&gt;me&lt;/b&gt;")
        for raw in ("<img src=x>", "<script>text</script>", "a<br>\n<b>"):
            self.assertNotIn("<", render_creator_bio(raw).replace("<br>", ""))

    def test_editor_markup(self):
        rich = '<p><strong>Hello</strong> <span class="note">猫</span></p>'
        self.assertEqual(clean_build_text(rich), rich)
        for href in ("https://example.org", "http://example.org", "mailto:a@example.org", "/builds/"):
            link = f'<a href="{href}">link</a>'
            self.assertEqual(clean_build_text(link), link)
        self.assertEqual(len(clean_build_text("x" * 50001)), 50000)

    def test_editor_filters_attributes_and_links(self):
        for url in ("javascript:invalid", "data:text/plain,test", "file:///invalid"):
            self.assertEqual(clean_build_text(f'<a href="{url}">x</a>'), "<a>x</a>")
        self.assertEqual(
            clean_build_text('<p style="color:red" onclick="bad">hi<!--hide-->'), "<p>hi</p>"
        )
        self.assertEqual(clean_build_text("<script>text</script>"), "text")

    def test_dependency_and_call_sites(self):
        app = Path(__file__).resolve().parent
        requirements = (app.parent / "requirements.txt").read_text().lower().splitlines()
        self.assertFalse(any(line.startswith("bleach==") for line in requirements))
        for path in (app / "views.py", app / "eso/build_views.py"):
            self.assertNotIn("import bleach", path.read_text())
