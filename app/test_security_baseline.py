import hashlib
import json
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parent.parent


class SecurityDependencyBaselineTests(SimpleTestCase):
    def test_security_patched_dependencies_remain_pinned(self):
        requirements = (ROOT / 'requirements.txt').read_text(encoding='utf-8')
        for requirement in (
            'Django==5.2.19',
            'aiohttp==3.14.5',
            'Authlib==1.9.10',
            'cryptography==50.0.0',
            'h2==4.4.1',
            'hpack==4.2.0',
            'sqlparse==0.6.0',
        ):
            self.assertIn(requirement, requirements)

    def test_operator_scanners_are_not_production_runtime_dependencies(self):
        requirements = (ROOT / 'requirements.txt').read_text(encoding='utf-8')
        self.assertNotIn('\nsafety==', requirements.casefold())
        self.assertNotIn('\nsafety-schemas==', requirements.casefold())
        self.assertNotIn('\nnltk==', requirements.casefold())

    def test_dompurify_is_patched_and_served_locally(self):
        template = (ROOT / 'app/templates/base.html').read_text(encoding='utf-8')
        package = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))
        package_lock = json.loads(
            (ROOT / 'package-lock.json').read_text(encoding='utf-8')
        )
        vendored_asset = (
            ROOT / 'app/static/vendor/dompurify/purify.min.js'
        ).read_bytes()

        self.assertEqual(package['dependencies']['dompurify'], '3.4.17')
        self.assertEqual(
            package_lock['packages']['']['dependencies']['dompurify'],
            '3.4.17',
        )
        self.assertEqual(
            package_lock['packages']['node_modules/dompurify']['version'],
            '3.4.17',
        )
        self.assertIn(
            "vendor/dompurify/purify.min.js' %}?v=3.4.17",
            template,
        )
        self.assertIn(b'DOMPurify 3.4.17', vendored_asset[:300])
        self.assertEqual(
            hashlib.sha256(vendored_asset).hexdigest(),
            'cd37898f9782adf54820c413191b5691803f0f137c799d6edcfd38523b4c2c31',
        )
        self.assertNotIn('cdn.jsdelivr.net/npm/dompurify', template)
        self.assertNotIn('dompurify@3.0.6', template)

    def test_alpine_uses_the_local_csp_build(self):
        template = (ROOT / 'app/templates/base.html').read_text(encoding='utf-8')
        self.assertIn(
            "vendor/alpine-csp/alpine-csp-3.14.1.min.js",
            template,
        )
        self.assertNotIn('unpkg.com/alpinejs', template)
        self.assertTrue(
            (ROOT / 'app/static/vendor/alpine-csp/alpine-csp-3.14.1.min.js').is_file()
        )

    def test_csrf_uses_the_masked_document_token(self):
        template = (ROOT / 'app/templates/base.html').read_text(encoding='utf-8')
        helper = (ROOT / 'app/static/js/csrf.js').read_text(encoding='utf-8')
        self.assertIn('<meta name="csrf-token" content="{{ csrf_token }}">', template)
        self.assertIn("static 'js/csrf.js'", template)
        self.assertIn('meta[name="csrf-token"]', helper)
        self.assertNotIn('document.cookie', helper)


class SecurityConfigurationBaselineTests(SimpleTestCase):
    def test_csp_denies_plugins_and_constrains_base_and_forms(self):
        self.assertEqual(settings.CSP_OBJECT_SRC, ("'none'",))
        self.assertEqual(settings.CSP_BASE_URI, ("'self'",))
        self.assertEqual(
            set(settings.CSP_FORM_ACTION),
            {
                "'self'",
                'https://billing.stripe.com',
                'https://checkout.stripe.com',
            },
        )

    def test_csp_requires_nonces_instead_of_allowing_inline_code(self):
        self.assertNotIn("'unsafe-inline'", settings.CSP_SCRIPT_SRC)
        self.assertNotIn("'unsafe-inline'", settings.CSP_STYLE_SRC)
        self.assertNotIn("'unsafe-eval'", settings.CSP_SCRIPT_SRC)
        self.assertEqual(settings.CSP_SCRIPT_SRC_ATTR, ("'none'",))
        self.assertEqual(settings.CSP_STYLE_SRC_ATTR, ("'none'",))
        self.assertEqual(
            set(settings.CSP_INCLUDE_NONCE_IN),
            {'script-src', 'style-src'},
        )

    def test_security_cookies_are_hardened(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertTrue(settings.SESSION_COOKIE_SECURE)
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)
        self.assertTrue(settings.CSRF_COOKIE_SECURE)

    def test_production_app_log_level_is_not_debug(self):
        if not settings.DEBUG:
            self.assertEqual(settings.LOGGING['loggers']['app']['level'], 'INFO')
