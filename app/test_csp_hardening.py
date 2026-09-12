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
        yield from self.template_root.rglob('*.js')

    def test_templates_do_not_use_inline_style_or_event_attributes(self):
        offenders = []
        for path in self.template_root.rglob('*.html'):
            source = path.read_text(encoding='utf-8')
            if re.search(r'<[^>]*\sstyle\s*=', source):
                offenders.append(f'{path}: inline style attribute')
            if re.search(r'<[^>]*\son[a-z]+\s*=', source):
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
        offenders = [
            str(path)
            for path in self.template_root.rglob('*.html')
            if ' - ' in path.read_text(encoding='utf-8')
        ]

        self.assertEqual(offenders, [])

    def test_public_profile_styles_are_not_injected_through_javascript(self):
        profile_template = (
            self.template_root
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'public_profile.html'
        )
        source = profile_template.read_text(encoding='utf-8')

        self.assertNotIn('document.head.insertAdjacentHTML', source)
        self.assertIn('<style nonce="{{ request.csp_nonce }}">', source)
        self.assertIn('.active-shelf-tab {', source)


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

    def test_oversized_report_is_rejected_before_logging(self):
        response = self.client.post(
            '/csp-violations/',
            data='x' * (16 * 1024 + 1),
            content_type='application/csp-report',
        )

        self.assertEqual(response.status_code, 413)

    def test_logged_fields_are_single_line_truncated_and_secret_redacted(self):
        with self.assertLogs('app.views', level='WARNING') as captured:
            response = self.client.post(
                '/csp-violations/',
                data=json.dumps({
                    'csp-report': {
                        'violated-directive': 'script-src\nFAKE LOG ENTRY',
                        'blocked-uri': 'https://example.test/a?key=do-not-log',
                        'document-uri': 'https://testserver/' + ('a' * 800),
                    },
                }),
                content_type='application/csp-report',
            )

        output = ' '.join(captured.output)
        self.assertEqual(response.status_code, 204)
        self.assertNotIn('\n', output)
        self.assertNotIn('do-not-log', output)
        self.assertIn('[REDACTED]', output)
        self.assertLess(len(output), 1800)
