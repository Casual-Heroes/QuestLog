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
        social_root = Path(__file__).resolve().parents[1] / 'templates' / 'questlog_web'
        shared_root = (
            Path(__file__).resolve().parents[2]
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        cls.profile = (social_root / 'profile.html').read_text(encoding='utf-8')
        cls.profile_edit = (social_root / 'profile_edit.html').read_text(encoding='utf-8')
        cls.settings = (shared_root / 'settings.html').read_text(encoding='utf-8')

    def test_avatar_uploads_explicitly_request_json(self):
        self.assertIn("headers: { 'Accept': 'application/json' }", self.profile)
        self.assertIn("headers: { 'Accept': 'application/json' }", self.settings)

    def test_profile_pages_offer_banner_file_uploads(self):
        self.assertIn('data-csp-change="uploadBannerFile(this)"', self.profile)
        self.assertIn("csrfFetch('/api/upload/banner/'", self.profile)
        self.assertIn('data-csp-change="uploadProfileBanner(this)"', self.profile_edit)
        self.assertIn("csrfFetch('/api/upload/banner/'", self.profile_edit)
