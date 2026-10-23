import gzip
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

from app.questlog_web.helpers import (
    _WEB_USER_NAV_CACHE_ATTRIBUTES,
    _apply_cached_web_user_navigation,
)


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent


class QuestLogPerformanceBudgetTests(SimpleTestCase):
    def test_render_blocking_tailwind_bundle_stays_within_budget(self):
        stylesheet = (
            REPOSITORY_ROOT
            / 'app/questlog_web/static/questlog_web/css/tailwind.min.css'
        )
        stylesheet_bytes = stylesheet.read_bytes()
        # Tailwind 4 emits modern compatibility properties that increase the
        # raw artifact while remaining compact over production compression.
        self.assertLessEqual(len(stylesheet_bytes), 525_000)
        self.assertLessEqual(len(gzip.compress(stylesheet_bytes)), 60_000)

    def test_dynamic_theme_classes_survive_the_reduced_safelist(self):
        stylesheet = (
            REPOSITORY_ROOT
            / 'app/questlog_web/static/questlog_web/css/tailwind.min.css'
        ).read_text(encoding='utf-8')
        for selector in (
            '.text-emerald-400',
            '.bg-emerald-600\\/20',
            '.hover\\:bg-emerald-600\\/30:hover',
            '.hover\\:border-emerald-500\\/50:hover',
            '.focus\\:border-emerald-500:focus',
            '.accent-emerald-500',
            '.ring-emerald-500\\/50',
            '.bg-emerald-900\\/60',
            '.from-emerald-900\\/30',
        ):
            self.assertIn(selector, stylesheet)

    def test_base_template_uses_versioned_local_artwork_delivery(self):
        base_template = (
            REPOSITORY_ROOT / 'app/templates/base.html'
        ).read_text(encoding='utf-8')
        self.assertIn(
            "tailwind.min.css' %}?v=20261007-1",
            base_template,
        )
        self.assertNotIn(
            '<link rel="preconnect" href="https://images.igdb.com"',
            base_template,
        )

    def test_shared_render_path_uses_local_deferred_dependencies(self):
        base_template = (
            REPOSITORY_ROOT / 'app/templates/base.html'
        ).read_text(encoding='utf-8')
        self.assertIn(
            "static 'vendor/fontawesome/css/all.min.css'",
            base_template,
        )
        self.assertIn(
            "defer src=\"{% static 'vendor/dompurify/purify.min.js'",
            base_template,
        )
        self.assertIn(
            "defer src=\"{% static 'js/xss-protection.js'",
            base_template,
        )
        self.assertNotIn('cdnjs.cloudflare.com/ajax/libs/font-awesome', base_template)
        self.assertNotIn('cdn.jsdelivr.net/npm/dompurify', base_template)
        self.assertLess(
            base_template.index('vendor/fontawesome/css/all.min.css'),
            base_template.index('questlog_web/csp_event_bindings.js'),
        )

    def test_device_vault_scripts_do_not_block_ordinary_pages(self):
        base_web = (
            REPOSITORY_ROOT
            / 'app/questlog_web/templates/questlog_web/base_web.html'
        ).read_text(encoding='utf-8')
        device_block = base_web.split(
            '{% block device_vault_assets %}', 1
        )[1].split('{% endblock %}', 1)[0]
        self.assertIn('device_build_vault.js', device_block)
        self.assertIn('device_build_import.js', device_block)
        self.assertEqual(device_block.count(' defer '), 2)
        self.assertNotIn('device_build_share.js', device_block)
        self.assertNotIn('device_journey_vault.js', device_block)
        self.assertIn(
            'defer src="{% static \'questlog_web/global_create.js\'',
            base_web,
        )
        self.assertIn(
            'defer src="{% static \'questlog_web/contextual_activity.js\'',
            base_web,
        )

        templates = (
            'app/questlog_web/templates/questlog_web/soulslike_builder.html',
            'app/remnant_2/templates/questlog_web/r2_builder.html',
            'app/crimson_desert/templates/questlog_web/crimson_desert_builder.html',
            'app/questlog_web/templates/questlog_web/my_questlog_guest.html',
            'app/questlog_web/templates/questlog_web/sl_runs_guest.html',
        )
        for relative_path in templates:
            source = (REPOSITORY_ROOT / relative_path).read_text(encoding='utf-8')
            self.assertIn('{% block device_vault_assets %}', source)

    def test_production_static_and_media_responses_are_browser_cached(self):
        nginx = (
            REPOSITORY_ROOT / 'deploy/nginx/questlog-production.conf'
        ).read_text(encoding='utf-8')
        static_block = nginx.split('location /static/ {', 1)[1].split('}', 1)[0]
        media_block = nginx.split('location /media/ {', 1)[1].split('}', 1)[0]
        self.assertIn('expires 7d;', static_block)
        self.assertIn('expires 7d;', media_block)

    def test_navigation_cache_requires_a_complete_user_scoped_payload(self):
        user = SimpleNamespace()
        complete = {
            attribute: [] if attribute.endswith('guilds') else None
            for attribute in _WEB_USER_NAV_CACHE_ATTRIBUTES
        }
        complete['has_community'] = True
        self.assertTrue(_apply_cached_web_user_navigation(user, complete))
        self.assertTrue(user.has_community)
        self.assertEqual(user.owned_fluxer_guilds, [])

        incomplete = dict(complete)
        incomplete.pop('primary_community_name')
        self.assertFalse(
            _apply_cached_web_user_navigation(SimpleNamespace(), incomplete)
        )
