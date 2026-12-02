from django.test import SimpleTestCase

from app.corvus_gateway.game_services import field_parts
from app.discovery_library.views_game_library import _cover_search_names
from app.dragons_dogma_2.catalog import _is_internal_text_key, _public_text


class CodeQLFollowupTests(SimpleTestCase):
    def test_dd2_internal_keys_and_player_facing_names(self):
        for key in ("JOB1_sword", "mes_label_text", "npc42_area__town"):
            with self.subTest(key=key):
                self.assertTrue(_is_internal_text_key(key))
                self.assertEqual(_public_text(key), "")
        for label in ("npc42_area", "The Nameless Village", "job9_" + "0_" * 100 + "!"):
            with self.subTest(label=label):
                self.assertFalse(_is_internal_text_key(label))
                self.assertEqual(_public_text(label), label)

    def test_corvus_dotted_paths_keep_the_segment_limit(self):
        parts = ["player_1"] * 16
        self.assertEqual(field_parts(".".join(parts)), parts)
        self.assertEqual(field_parts("/a~1b/~0c"), ["a/b", "~c"])
        for value in (".".join(parts + ["extra"]), "player..name", "player.name "):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "invalid field"):
                field_parts(value)

    def test_cover_lookup_keeps_title_and_only_strips_recognized_suffix(self):
        self.assertEqual(_cover_search_names("Example (Deluxe) [Public Test Realm]"),
                         ["Example (Deluxe) [Public Test Realm]", "Example (Deluxe)"])
        self.assertEqual(_cover_search_names("Example [Definitive Edition]"),
                         ["Example [Definitive Edition]"])
        self.assertEqual(_cover_search_names("Example" + " " * 320 + "(Edition)"),
                         ["Example" + " " * 320 + "(Edition)"])

    def test_rune_effect_stat_and_annotation(self):
        from app.corvus_gateway.build_audit import _rune_stat_delta
        from app.questlog_web.soulslike_database_release import _parse_rune_stat

        for effect, expected in (
            ("Binding rune: +2 Vigor", ("vigor", 2)),
            ("+12 (each copy) Strength  ", ("strength", 12)),
            ("+3 (includes (+6 inside) Arcane", ("arcane", 3)),
            ("+3 () Faith", None),
            ("+3 Faith and Fire", None),
        ):
            with self.subTest(effect=effect):
                self.assertEqual(_parse_rune_stat(effect), expected)
        self.assertEqual(_rune_stat_delta("+12 (each copy) Strength", 2), {"strength": 24})

    def test_boss_identifier_keeps_registry_punctuation(self):
        from app.questlog_web.views_soulslike import _boss_identifier

        self.assertEqual(
            _boss_identifier(" <b>Nox Swordstress &amp; Nox Priest</b> "),
            "Nox Swordstress & Nox Priest",
        )
        self.assertEqual(_boss_identifier("Boss > Phase <incomplete"), "Boss > Phase <incomplete")
