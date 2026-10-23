import json
import re
from pathlib import Path

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.csp_report_only_middleware import StrictCSPReportOnlyMiddleware


class CSPTemplateSourceTests(SimpleTestCase):
    template_root = Path(__file__).resolve().parent

    def _source_files(self):
        yield from self.template_root.rglob('*.html')
        yield from (
            path
            for path in self.template_root.rglob('*.js')
            if 'vendor' not in path.parts
        )

    def test_templates_do_not_use_inline_style_or_event_attributes(self):
        offenders = []
        for path in self.template_root.rglob('*.html'):
            source = path.read_text(encoding='utf-8')
            if re.search(r'\sstyle\s*=', source):
                offenders.append(f'{path}: inline style attribute')
            if re.search(r'\son[a-z]+\s*=', source):
                offenders.append(f'{path}: inline event attribute')

        self.assertEqual(offenders, [])

    def test_frontend_sources_do_not_write_style_attributes_directly(self):
        patterns = (
            re.compile(r'\.style\.[A-Za-z_$][\w$]*\s*='),
            re.compile(r'\.style\.cssText'),
            re.compile(r'\.style\.setProperty'),
            re.compile(r'setAttribute\(\s*[\'"]style[\'"]'),
        )
        offenders = []
        for path in self._source_files():
            source = path.read_text(encoding='utf-8')
            if any(pattern.search(source) for pattern in patterns):
                offenders.append(str(path))

        self.assertEqual(offenders, [])

    def test_templates_do_not_contain_em_dashes(self):
        forbidden_character = chr(0x2014)
        offenders = [
            str(path)
            for path in self.template_root.rglob('*.html')
            if forbidden_character in path.read_text(encoding='utf-8')
            or '&#8212;' in path.read_text(encoding='utf-8')
            or '&mdash;' in path.read_text(encoding='utf-8')
        ]

        self.assertEqual(offenders, [])

    def test_public_profile_styles_are_not_injected_through_javascript(self):
        profile_template = (
            self.template_root
            / 'communities_social'
            / 'templates'
            / 'questlog_web'
            / 'public_profile.html'
        )
        source = profile_template.read_text(encoding='utf-8')

        self.assertNotIn('document.head.insertAdjacentHTML', source)
        self.assertIn('<style nonce="{{ request.csp_nonce }}">', source)
        self.assertIn('.active-shelf-tab {', source)

    def test_frontend_sources_do_not_use_document_write(self):
        offenders = []
        for path in self._source_files():
            source = path.read_text(encoding='utf-8')
            if re.search(r'\bdocument\s*\.\s*writeln?\s*\(', source):
                offenders.append(str(path))

        self.assertEqual(offenders, [])

    def test_aikido_named_dynamic_html_sinks_are_safe(self):
        flair_template = (
            self.template_root
            / 'fluxer_guild'
            / 'templates'
            / 'questlog_web'
            / 'fluxer_guild_flair.html'
        )
        sanitized_templates = (
            self.template_root
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'partials'
            / 'member_home.html',
        )
        flair_source = flair_template.read_text(encoding='utf-8')
        self.assertNotIn('tr.innerHTML =', flair_source)
        self.assertIn('emoji.textContent = String(flair.emoji)', flair_source)
        self.assertIn("nameInput.value = String(flair.flair_name || '')", flair_source)

        for template in sanitized_templates:
            source = template.read_text(encoding='utf-8')
            self.assertIn('DOMPurify.sanitize(', source, str(template))

    def test_declarative_navigation_rejects_untrusted_schemes(self):
        bindings = (
            self.template_root
            / 'questlog_web'
            / 'static'
            / 'questlog_web'
            / 'csp_event_bindings.js'
        ).read_text(encoding='utf-8')
        self.assertIn('function trustedNavigationUrl(', bindings)
        self.assertIn("['https:', 'http:'].includes(destination.protocol)", bindings)
        self.assertNotIn(
            'window.location.assign(navigateButton.dataset.navigate)',
            bindings,
        )

    def test_frontend_does_not_read_the_csrf_cookie(self):
        patterns = (
            re.compile(r'document\.cookie[^\n]*csrftoken'),
            re.compile(r"startsWith\([\"']csrftoken="),
            re.compile(r"getCookie\([\"']csrftoken[\"']\)"),
        )
        offenders = []
        for path in self._source_files():
            source = path.read_text(encoding='utf-8')
            if any(pattern.search(source) for pattern in patterns):
                offenders.append(str(path))

        self.assertEqual(offenders, [])


class StrictCSPReportOnlyMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @override_settings(
        CSP_STRICT_REPORT_ONLY_POLICY=(
            "default-src 'self'; script-src-attr 'none'; object-src 'none'"
        )
    )
    def test_adds_candidate_policy_to_html(self):
        middleware = StrictCSPReportOnlyMiddleware(
            lambda request: HttpResponse('<html></html>')
        )

        response = middleware(self.factory.get('/'))

        policy = response['Content-Security-Policy-Report-Only']
        self.assertIn("script-src-attr 'none'", policy)
        self.assertIn("object-src 'none'", policy)

    @override_settings(CSP_STRICT_REPORT_ONLY_POLICY="default-src 'self'")
    def test_does_not_add_policy_to_non_html_response(self):
        middleware = StrictCSPReportOnlyMiddleware(
            lambda request: HttpResponse('{}', content_type='application/json')
        )

        response = middleware(self.factory.get('/api/example/'))

        self.assertNotIn('Content-Security-Policy-Report-Only', response)

    @override_settings(
        CSP_STRICT_REPORT_ONLY_POLICY=(
            "script-src 'self'; style-src 'self'; object-src 'none'"
        )
    )
    def test_authorizes_the_request_nonce_for_script_and_style_blocks(self):
        request = self.factory.get('/')
        request._csp_nonce = 'test-nonce'
        middleware = StrictCSPReportOnlyMiddleware(
            lambda incoming_request: HttpResponse('<html></html>')
        )

        response = middleware(request)

        policy = response['Content-Security-Policy-Report-Only']
        self.assertIn("script-src 'nonce-test-nonce' 'self'", policy)
        self.assertIn("style-src 'nonce-test-nonce' 'self'", policy)

    @override_settings(
        CSP_STRICT_REPORT_ONLY_POLICY=(
            "script-src 'self'; style-src 'self'; object-src 'none'"
        )
    )
    def test_adds_nonce_to_django_json_script_blocks(self):
        request = self.factory.get('/')
        request._csp_nonce = 'test-nonce'
        middleware = StrictCSPReportOnlyMiddleware(
            lambda incoming_request: HttpResponse(
                '<script id="catalog-data" type="application/json">'
                '{"safe": true}</script>'
            )
        )

        response = middleware(request)

        self.assertIn(
            b'<script nonce="test-nonce" id="catalog-data" '
            b'type="application/json">',
            response.content,
        )


@override_settings(SECURE_SSL_REDIRECT=False)
class CSPViolationReportTests(SimpleTestCase):
    def test_successful_report_returns_an_empty_204_response(self):
        response = self.client.post(
            '/csp-violations/',
            data=json.dumps({
                'csp-report': {
                    'violated-directive': 'script-src',
                    'blocked-uri': 'inline',
                    'document-uri': 'http://testserver/',
                },
            }),
            content_type='application/csp-report',
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')

    def test_rate_limited_report_is_silently_accepted(self):
        with self.settings(RATELIMIT_ENABLE=True):
            for _ in range(35):
                response = self.client.post(
                    '/csp-violations/',
                    data=json.dumps({
                        'csp-report': {
                            'violated-directive': 'style-src-attr',
                            'blocked-uri': 'inline',
                            'document-uri': 'http://testserver/survival/',
                        },
                    }),
                    content_type='application/csp-report',
                    REMOTE_ADDR='192.0.2.50',
                )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')
