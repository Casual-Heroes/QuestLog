from pathlib import Path
from unittest.mock import patch

from django.template.loader import get_template
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.hub_access import HubAccessMiddleware, resolve_hub_access_target
from app.questlog_web.views_pages import sl_my_builds


class GuestBuildWorkshopTests(SimpleTestCase):
    def test_my_builds_route_is_always_public_at_the_access_boundary(self):
        request = RequestFactory().get('/soulslike/my-builds/')
        middleware = HubAccessMiddleware(lambda _request: HttpResponse())

        self.assertEqual(
            resolve_hub_access_target(request.path_info),
            ('soulslike', 'my_builds'),
        )
        with patch(
            'app.questlog_web.hub_access.load_hub_access_policy',
            side_effect=AssertionError('public route must not load access policy'),
        ):
            self.assertIsNone(middleware.process_view(request, sl_my_builds, (), {}))

    def test_anonymous_visitor_gets_device_build_workshop_without_redirect(self):
        request = RequestFactory().get('/soulslike/my-builds/')
        request.session = {}

        with (
            patch('app.questlog_web.helpers.get_web_user', return_value=None),
            patch('app.questlog_web.views_pages.render') as render,
        ):
            response = sl_my_builds(request)

        self.assertIs(response, render.return_value)
        render.assert_called_once_with(
            request,
            'questlog_web/sl_my_builds_guest.html',
            {'web_user': None, 'active_page': 'sl_my_builds'},
        )

    def test_guest_workshop_exposes_local_build_controls(self):
        source = Path(
            'app/questlog_web/templates/questlog_web/sl_my_builds_guest.html',
        ).read_text(encoding='utf-8')

        self.assertIn('QuestLogDeviceBuildVault', source)
        self.assertIn("vault.list()", source)
        self.assertIn("'&device_build='", source)
        self.assertIn('Download backup', source)
        self.assertIn('Restore backup', source)

    def test_guest_workshop_template_renders(self):
        request = RequestFactory().get('/soulslike/my-builds/')
        request.csp_nonce = 'test-nonce'

        content = get_template(
            'questlog_web/sl_my_builds_guest.html'
        ).render({'request': request, 'web_user': None})

        self.assertIn('You do not need an account', content)
        self.assertIn('device_build_vault.js', content)
