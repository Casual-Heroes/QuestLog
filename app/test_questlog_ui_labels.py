import unittest
from pathlib import Path

from app.templatetags.questlog_ui import humanize_identifier


ROOT = Path(__file__).resolve().parents[1]


class QuestLogUiLabelTests(unittest.TestCase):
    def test_internal_identifiers_never_render_underscores(self):
        for identifier, expected in (
            ("stream_arena_play", "Stream Arena Play"),
            ("mortal_shell_2", "Mortal Shell 2"),
            ("my_questlog", "My QuestLog"),
            ("hp_unlock", "HP Unlock"),
        ):
            label = humanize_identifier(identifier)
            self.assertEqual(label, expected)
            self.assertNotIn("_", label)

    def test_topbar_has_intentional_arena_names_and_safe_fallback(self):
        source = (
            ROOT / "app/questlog_web/templates/questlog_web/partials/"
            "topbar_context_label.html"
        ).read_text(encoding="utf-8")
        self.assertIn("stream_arena_play' %}Stream Arena", source)
        self.assertIn("{% elif active_page %}QuestLog", source)
        self.assertNotIn("active_page|title", source)


if __name__ == "__main__":
    unittest.main()
