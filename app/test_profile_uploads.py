import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.helpers import web_verified_required


class VerifiedApiDecoratorTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @patch('app.questlog_web.helpers.get_web_user')
    def test_unverified_api_upload_receives_json_instead_of_redirect(self, get_user):
        get_user.return_value = SimpleNamespace(email_verified=False)

        @web_verified_required
        def endpoint(request):
            return JsonResponse({'success': True})

        response = endpoint(self.factory.post('/api/upload/avatar/'))

        self.assertEqual(response.status_code, 403)
        self.assertNotIn('Location', response)
        self.assertEqual(json.loads(response.content)['code'], 'verify_email')

    @patch('app.questlog_web.helpers.get_web_user')
    def test_unverified_browser_page_keeps_page_redirect_behavior(self, get_user):
        get_user.return_value = SimpleNamespace(email_verified=False)

        @web_verified_required
        def page(request):
            return JsonResponse({'success': True})

        response = page(self.factory.get('/profile/'))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/profile/?verify_required=1')


class ProfileUploadTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        cls.profile = (root / 'profile.html').read_text(encoding='utf-8')
        cls.profile_edit = (root / 'profile_edit.html').read_text(encoding='utf-8')
        cls.settings = (root / 'settings.html').read_text(encoding='utf-8')
        cls.creator_register = (root / 'creator_register.html').read_text(encoding='utf-8')
        cls.public_profile = (root / 'public_profile.html').read_text(encoding='utf-8')
        cls.creators = (root / 'creators.html').read_text(encoding='utf-8')
        cls.discovery_view = (
            Path(__file__).resolve().parent / 'questlog_web' / 'views_discovery.py'
        ).read_text(encoding='utf-8')

    def test_avatar_uploads_explicitly_request_json(self):
        self.assertIn("headers: { 'Accept': 'application/json' }", self.profile)
        self.assertIn("headers: { 'Accept': 'application/json' }", self.settings)

    def test_profile_pages_offer_banner_file_uploads(self):
        self.assertIn('data-csp-change="uploadBannerFile(this)"', self.profile)
        self.assertIn("csrfFetch('/api/upload/banner/'", self.profile)
        self.assertIn('data-csp-change="uploadProfileBanner(this)"', self.profile_edit)
        self.assertIn("csrfFetch('/api/upload/banner/'", self.profile_edit)

    def test_connected_accounts_teaser_uses_shared_provider_summary(self):
        teaser = self.profile.split(
            '<!-- Connected accounts teaser -->', 1,
        )[1].split('<!-- Invite Friends -->', 1)[0]

        self.assertIn('connected_account_summary', teaser)
        self.assertIn('{{ account.name }}', teaser)

    def test_root_creator_link_is_editable_saved_and_public(self):
        self.assertIn('id="rootUrl"', self.creator_register)
        self.assertIn('value="{{ profile.root_url|default:\'\' }}"', self.creator_register)
        self.assertIn("root_url: val('rootUrl')", self.creator_register)
        self.assertIn("profile.root_url = _validate_creator_url(data.get('root_url'), ('rootapp.gg', 'root.gg'))", self.discovery_view)
        self.assertIn("'root_url': _validate_creator_url(c.root_url, ('rootapp.gg', 'root.gg'))", self.discovery_view)
        self.assertIn('cp.root_url', self.public_profile)
        self.assertIn('creator.root_url', self.creators)

    def test_community_link_save_checks_the_actual_success_response(self):
        save_block = self.profile.split(
            'window.saveCommunityLink = async function', 1,
        )[1].split('window.clearCommunityLink', 1)[0]
        self.assertIn('res.ok && d.success', save_block)
        self.assertNotIn("d.id ? 'Saved!' : 'Failed'", save_block)
        self.assertIn('d.error || `Could not save (${res.status})`', save_block)
        self.assertIn('Network error  -  try again', save_block)
