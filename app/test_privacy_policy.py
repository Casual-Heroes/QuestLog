from pathlib import Path

from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app import views


ROOT = Path(__file__).resolve().parents[1]


class PrivacyPolicyRegressionTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_legacy_security_url_permanently_redirects_to_privacy(self):
        response = views.security_policy(self.factory.get('/security/'))

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], reverse('privacy'))

    def test_obsolete_security_template_is_removed(self):
        self.assertFalse((ROOT / 'app/templates/security.html').exists())

    def test_public_templates_do_not_link_to_retired_security_page(self):
        template_roots = (
            ROOT / 'app/templates',
            ROOT / 'app/questlog_web/templates',
        )
        stale_links = []
        for template_root in template_roots:
            for path in template_root.rglob('*.html'):
                if 'href="/security/"' in path.read_text(encoding='utf-8'):
                    stale_links.append(str(path.relative_to(ROOT)))

        self.assertEqual(stale_links, [])

    def test_policy_covers_current_questlog_data_flows(self):
        source = (ROOT / 'app/templates/privacy.html').read_text(encoding='utf-8')

        for expected in (
            'Effective October 4, 2026',
            'Your QuestLog activity',
            'QuestLog Bot and connected communities',
            'Standard messages are encrypted at rest',
            'end-to-end encryption',
            'Stripe processes subscription payments',
            'Builds and Journeys have their own visibility',
            'QuestLog Network',
            'machine-readable account export',
            'security@casual-heroes.com',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, source)

    def test_policy_does_not_make_retired_absolute_promises(self):
        source = (ROOT / 'app/templates/privacy.html').read_text(encoding='utf-8')

        self.assertNotIn('deleted after 30 days', source)
        self.assertNotIn('All server-to-server traffic', source)
        self.assertNotIn('no 30-day waiting periods', source)
