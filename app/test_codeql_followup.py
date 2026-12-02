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

    def test_registration_referrer_classifies_the_host(self):
        from app.questlog_web.views_auth import _registration_referrer_source

        for referrer, source in (
            ("", "direct"),
            ("https://discord.com/channels/123", "discord"),
            ("https://web.fluxer.app/", "fluxer"),
            ("https://www.google.co.uk/search", "google"),
            ("https://questlog.casual-heroes.com/", "internal"),
            ("https://example.invalid/article/discord.com", "referral"),
            ("https://discord.com.example.invalid/", "referral"),
            ("https://example.invalid/?next=google.com", "referral"),
        ):
            with self.subTest(referrer=referrer):
                self.assertEqual(_registration_referrer_source(referrer), source)

    def test_blocked_request_log_omits_request_details(self):
        from django.test import RequestFactory

        from app.security_middleware import SecurityMiddleware

        request = RequestFactory().get("/.env/fixture-label", REMOTE_ADDR="192.0.2.10")
        middleware = SecurityMiddleware(lambda _: self.fail("Blocked request reached its view"))
        with self.assertLogs("app.security_middleware", level="WARNING") as captured:
            self.assertEqual(middleware(request).status_code, 404)
        self.assertEqual(len(captured.records), 1)
        self.assertEqual(captured.records[0].getMessage(), "Blocked suspicious request path")

    def test_legacy_redirect_preserves_canonical_links_and_parameters(self):
        from django.test import RequestFactory

        from app.views import ql_legacy_redirect

        request = RequestFactory().get("/ql/discover/?tag=one&tag=two")
        response = ql_legacy_redirect(request, "discover/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/discover/?tag=one&tag=two")

class CanonicalRouteTests(SimpleTestCase):
    def test_legacy_stream_link_preserves_repeated_query_values(self):
        from app.stream_arena.views_site import stream_arena_play_legacy
        from django.test import RequestFactory
        request = RequestFactory().get('/stream-arena/play/demo/?mode=one&mode=two')
        from inspect import unwrap
        response = unwrap(stream_arena_play_legacy)(request, 'demo')
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], '/stream-arena/demo/?mode=one&mode=two')

    def test_convergence_download_uses_published_dataset_paths_and_digest(self):
        from hashlib import sha256
        from unittest.mock import patch
        from django.http import Http404
        from app.elden_ring_convergence import views
        data = b'synthetic catalog'
        with patch.object(views, '_DOWNLOAD_FILES', {
            'reference': (views.DATA / 'reference.json.gz', sha256(data).hexdigest()),
        }), patch('pathlib.Path.read_bytes', return_value=data) as read:
            self.assertEqual(views.download_bytes('reference'), data)
            with self.assertRaises(Http404):
                views.download_bytes('missing')
            read.assert_called_once()
