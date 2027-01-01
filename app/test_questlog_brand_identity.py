from pathlib import Path
import re

from django.test import SimpleTestCase


class QuestLogBrandIdentityTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        repo_app = Path(__file__).resolve().parent
        cls.template_root = repo_app / 'questlog_web' / 'templates' / 'questlog_web'
        cls.base_template = (repo_app / 'templates' / 'base.html').read_text(encoding='utf-8')
        cls.base_web_template = (cls.template_root / 'base_web.html').read_text(encoding='utf-8')
        cls.twitch_extension_css = (
            repo_app / 'questlog_web' / 'static' / 'questlog_web'
            / 'twitch_extension' / 'styles.css'
        ).read_text(encoding='utf-8')
        cls.gamers_template = (
            repo_app / 'communities_social' / 'templates'
            / 'questlog_web' / 'gamers.html'
        ).read_text(encoding='utf-8')
        cls.library_views = (
            repo_app / 'discovery_library' / 'views_game_library.py'
        ).read_text(encoding='utf-8')
        cls.questlog_templates = '\n'.join(
            template.read_text(encoding='utf-8')
            for template in cls.template_root.rglob('*.html')
        )
        cls.new_soulslike_surfaces = {
            name: (cls.template_root / name).read_text(encoding='utf-8')
            for name in (
                'soulslike_boss_detail.html',
                'soulslike_weapon_detail.html',
                'soulslike_database.html',
                'soulslike_builder.html',
                'soulslike_hub.html',
                'sl_runs.html',
                'sl_my_builds.html',
                'sl_community_runs.html',
                'soulslike_builds_browse.html',
            )
        }

    def test_player_discovery_uses_questlog_identity(self):
        self.assertIn('QuestLog Players', self.gamers_template)
        self.assertNotIn('CH Members Playing', self.gamers_template)
        self.assertNotIn('See CH members', self.gamers_template)

    def test_questlog_overrides_parent_brand_metadata(self):
        self.assertIn('{% block og_image_alt %}', self.base_template)
        self.assertIn('{% block favicon %}', self.base_template)
        self.assertNotIn('Casual Heroes Content', self.base_template)
        self.assertNotIn('QuestLogBot', self.base_template)
        self.assertNotIn('{% block footer_socials %}', self.base_template)
        self.assertIn('{% block og_title %}{{ site_card.title|default:"QuestLog - Keep What You Play" }}{% endblock %}', self.base_web_template)
        self.assertIn('{% block og_image_alt %}{{ site_card.alt|default:"QuestLog Logo" }}{% endblock %}', self.base_web_template)
        self.assertIn("{% static 'img/siteassets/ql-logo.png' %}", self.base_web_template)

    def test_casual_heroes_is_attribution_not_questlog_product_label(self):
        self.assertNotIn('Casual Heroes Content', self.base_template)
        self.assertNotIn('QuestLogBot', self.base_template)
        stale_product_copy = (
            'CH Members Playing',
            'See CH members',
            'CH Leaderboard',
            'CH Members Going',
            'CH Content',
            'Casual Heroes picks',
            'from the Casual Heroes community',
            'Manage Casual Heroes',
        )
        for stale_copy in stale_product_copy:
            with self.subTest(stale_copy=stale_copy):
                self.assertNotIn(stale_copy, self.questlog_templates)

    def test_play_together_notifications_name_questlog_players(self):
        self.assertIn(
            'QuestLog players want to play {name} together',
            self.library_views,
        )
        self.assertNotIn('CH members want to play', self.library_views)

    def test_dark_theme_preserves_text_hierarchy_without_forcing_white(self):
        self.assertNotIn('color: #ffffff !important', self.base_web_template)
        self.assertIn('--ql-text-heading: #e2ded6', self.base_web_template)
        self.assertIn('--ql-text-primary: #c7c3bb', self.base_web_template)
        self.assertIn('--ql-text-secondary: #aaa7a1', self.base_web_template)
        self.assertIn(
            '--ql-font-ui: ui-sans-serif, system-ui,',
            self.base_web_template,
        )
        self.assertIn('font-synthesis: none', self.base_web_template)
        self.assertIn('text-rendering: auto', self.base_web_template)
        self.assertIn('.font-black', self.base_web_template)
        self.assertIn('font-weight: 700 !important', self.base_web_template)
        self.assertIn('text-shadow: none !important', self.base_web_template)
        self.assertIn(
            '.text-gray-500, .text-neutral-500',
            self.base_web_template,
        )

    def test_questlog_typography_uses_only_self_hosted_fonts(self):
        typography_sources = '\n'.join((
            self.base_template,
            self.base_web_template,
            self.questlog_templates,
            self.twitch_extension_css,
        ))
        self.assertNotIn('fonts.googleapis.com', typography_sources)
        self.assertNotIn('fonts.gstatic.com', typography_sources)
        faces = re.findall(r'@font-face\s*\{([^}]*)\}', typography_sources)
        self.assertTrue(faces)
        for face in faces:
            self.assertRegex(face, r'src:\s*url\("/static/questlog_web/fonts/[\w-]+\.woff2"\)')
        self.assertNotRegex(typography_sources, r'font-family\s*:\s*Inter\b')

    def test_new_soulslike_surfaces_do_not_add_glyph_glow(self):
        text_glow = re.compile(
            r'text-shadow\s*:\s*0\s+0\s+(?!0(?:px)?(?:\s|;))',
            re.IGNORECASE,
        )
        for name, template in self.new_soulslike_surfaces.items():
            with self.subTest(template=name):
                self.assertIsNone(text_glow.search(template))
