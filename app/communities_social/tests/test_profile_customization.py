from django.test import SimpleTestCase
from types import SimpleNamespace
from pathlib import Path

from app.templatetags.profile_identity import profile_avatar_attrs
from app.questlog_web.profile_customization import (
    DEFAULT_PROFILE_STYLE,
    _upgrade_profile_style,
    normalize_profile_style,
    public_theme_presets,
)


class ProfileCustomizationTests(SimpleTestCase):
    def test_defaults_are_complete_and_renderable(self):
        style = normalize_profile_style(None)

        for key, value in DEFAULT_PROFILE_STYLE.items():
            self.assertEqual(style[key], value)
        self.assertEqual(style["surface_rgba"], "rgba(23, 23, 23, 0.88)")
        self.assertEqual(style["banner_overlay_alpha"], "0.20")

    def test_untrusted_values_are_bounded(self):
        style = normalize_profile_style({
            "accent": "red; background:url(javascript:alert(1))",
            "avatar_shape": "clip-path:url(evil)",
            "banner_height": 99999,
            "banner_blur": -10,
            "card_opacity": "70",
            "show_stats": "yes",
        })

        self.assertEqual(style["accent"], DEFAULT_PROFILE_STYLE["accent"])
        self.assertEqual(style["avatar_shape"], "squircle")
        self.assertEqual(style["banner_height"], 320)
        self.assertEqual(style["banner_blur"], 0)
        self.assertEqual(style["card_opacity"], 70)
        self.assertFalse(style["show_stats"])

    def test_legacy_default_banner_height_is_upgraded(self):
        self.assertEqual(
            _upgrade_profile_style({"banner_height": 144}, 1)["banner_height"],
            224,
        )
        self.assertEqual(
            _upgrade_profile_style({"banner_height": 180}, 1)["banner_height"],
            180,
        )
        self.assertEqual(
            _upgrade_profile_style({"banner_height": 144}, 2)["banner_height"],
            144,
        )

    def test_presets_are_free_style_documents(self):
        presets = public_theme_presets()

        self.assertEqual(
            set(presets), {"midnight", "ember", "abyss", "verdant", "royal", "paper"}
        )
        for key, preset in presets.items():
            self.assertEqual(preset["theme"], key)
            self.assertRegex(preset["accent"], r"^#[0-9a-fA-F]{6}$")

    def test_avatar_identity_attributes_use_saved_frame_values(self):
        user = SimpleNamespace(
            profile_avatar_border="#12ab34",
            profile_avatar_glow="#456def",
            profile_avatar_border_width=4,
            profile_avatar_glow_strength=12,
        )

        attributes = str(profile_avatar_attrs(user))

        self.assertIn('data-profile-avatar="true"', attributes)
        self.assertIn('data-avatar-border="#12ab34"', attributes)
        self.assertIn('data-avatar-glow="#456def"', attributes)
        self.assertIn('data-avatar-border-width="4"', attributes)
        self.assertIn('data-avatar-glow-strength="12"', attributes)

    def test_owner_and_public_profiles_share_the_theme_renderer(self):
        templates = Path(__file__).resolve().parents[1] / "templates" / "questlog_web"
        include = '{% include "questlog_web/partials/profile_theme.html"'

        self.assertIn(include, (templates / "profile.html").read_text())
        self.assertIn(include, (templates / "public_profile.html").read_text())
